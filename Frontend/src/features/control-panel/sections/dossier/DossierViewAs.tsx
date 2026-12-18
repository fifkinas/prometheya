import { useMutation, useQuery } from '@tanstack/react-query';
import { Eye } from 'lucide-react';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { authKeys } from '@/api/queryKeys';
import { viewAsApi } from '@/api/viewAs.api';
import { Button, useToast } from '@/components/ui';
import { FULL_AUTHORITY_RANK, rankOf } from '@/lib/roles';

interface DossierViewAsProps {
    workerId: number;
    /** The bundle this person wears — the rank ladder is read off it. */
    workerRole: string;
    /**
     * That bundle's rank, as the staff row carries it («Л-2d», fix 8). The
     * shipped table knows the seven builtins and no post bundle, so without
     * this a foreman read as rank 0 — and so did the director on a post.
     */
    workerRank?: number | null;
    /** The reader's own bundle, the other half of the same ladder. */
    viewerRole: string;
}

/** The server's own sentence whenever it sent one; a plain fallback otherwise. */
function refusalText(error: unknown): string {
    if (error instanceof ApiError) {
        const detail = (error.data as { detail?: unknown } | null)?.detail;
        if (typeof detail === 'string' && detail.trim() !== '') return detail;
    }
    return 'Не вдалося увімкнути режим перегляду. Спробуйте ще раз.';
}

/**
 * «Подивитися очима» in the dossier («К-N15», owner 11.09.2026, question 18a).
 *
 * Rights are four layers deep since «Д1» — a bundle, a post clone, a personal
 * grant, a personal revocation — and reading those four off a matrix is not
 * the same thing as looking at the screen they add up to. This is the door
 * into that screen, and it is deliberately in the dossier rather than in a
 * settings tab: the question «чому він цього не бачить» is asked with the
 * person's card already open.
 *
 * Drawn only for a holder of `view_as_other`, read off the session answer the
 * app-wide overlays already keep in the cache rather than passed down four
 * components from the panel. Entering is not a confirmation-worthy act: it is
 * read-only, it ends itself in thirty minutes, and the banner it raises
 * carries the way out.
 */
export default function DossierViewAs({
    workerId,
    workerRole,
    workerRank = null,
    viewerRole,
}: DossierViewAsProps) {
    const toast = useToast();

    const { data: session } = useQuery({
        queryKey: authKeys.managementSession(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
    });
    const allowed = (session?.permissions ?? []).includes('view_as_other');

    const enter = useMutation({
        mutationFn: () => viewAsApi.enter(workerId),
        // The root page is the one door that lands everybody where they
        // belong — a panel holder in the panel, a worker in the cabinet — so
        // it is where the mode starts, whatever screen it was started from.
        // A full navigation, not a route change: every query in the cache was
        // answered about the real user.
        onSuccess: () => window.location.assign('/'),
        onError: (error) => toast.error(refusalText(error), 6000),
    });

    if (!allowed) return null;

    // The server's own bound, drawn before the click rather than after it: a
    // button that only teases a 403 is not a button. Both ranks come from the
    // server now — this session's off the same answer the right was read from,
    // the subject's off the staff row — and the shipped map is what either
    // falls back to when an older backend answered without them. Strictly
    // lower, except that rank 6 may look at rank 6 («Х-2», 07.10.2026).
    const targetRank = rankOf(workerRank, workerRole);
    const viewerRank = rankOf(session?.rank ?? null, viewerRole);
    const outranked =
        targetRank > viewerRank || (targetRank === viewerRank && viewerRank < FULL_AUTHORITY_RANK);

    return (
        <div className="rounded-lg border border-surface-hover bg-canvas p-4">
            <span className="overline inline-flex items-center gap-2">
                <Eye size={16} aria-hidden="true" className="shrink-0" />
                Перегляд очима цієї людини
            </span>
            <div className="mt-4 flex flex-col gap-3 border-t border-surface-hover pt-4">
                <p className="text-sm leading-relaxed text-ink-muted">
                    {outranked
                        ? 'Дивитися очима можна лише того, хто стоїть нижче за вас у драбині посад.'
                        : 'Сайт відкриється таким, яким його бачить ця людина: ті самі меню, екрани й відмови. Лише перегляд - змінити щось у цьому режимі не можна, і за 30 хвилин він вимкнеться сам.'}
                </p>
                <Button
                    variant="secondary"
                    className="self-start"
                    disabled={outranked}
                    isLoading={enter.isPending}
                    onClick={() => enter.mutate()}
                >
                    Подивитися очима
                </Button>
            </div>
        </div>
    );
}

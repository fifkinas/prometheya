import { useLocation } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight } from 'lucide-react';

import { authApi } from '@/api/authService';
import { foremanApi } from '@/api/foreman.api';
import { authKeys } from '@/api/queryKeys';
import { viewAsApi } from '@/api/viewAs.api';
import { Button, Modal } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';

import { isUnattendedRoute } from './unattendedRoutes';

/** «19.08.2026, 14:30» — the moment somebody else changed this person's rights. */
function formatStamp(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/**
 * Tells somebody their rights were changed, once, the next time they sign in.
 *
 * It cannot be a toast, and that is the whole reason this exists: changing a
 * role bumps `token_version`, which retires the person's cookie on the spot.
 * Whatever screen they had open answers 401 and empties — the owner met that
 * from the other side and read it as data loss. The server therefore stamps
 * the old role onto the worker row and this reads the stamp back after the
 * next login, when there is finally somebody to tell.
 *
 * One component for both directions: a promotion is read by somebody who now
 * signs in with a password, a demotion by somebody back on the QR code.
 */
export function RoleChangeNotice() {
    const location = useLocation();
    const queryClient = useQueryClient();
    // Set by every worker login and by the management login on the root page.
    const workerCode = useAuthStore((state) => state.workerCode);

    const unattended = isUnattendedRoute(location.pathname);

    // Shared with PasswordChangeGate — one request, two readers. Needed here
    // because the store above is not filled by the tablet's management login,
    // and a foreman who signs in there is exactly who a demotion concerns.
    const { data: session } = useQuery({
        queryKey: authKeys.managementSession(),
        queryFn: () => foremanApi.checkSession(),
        enabled: !unattended,
        retry: false,
    });

    const signedIn = Boolean(workerCode) || session?.status === 'success';

    // «К-N15»: in the view-as mode every GET is answered as the TARGET, and
    // `/auth/role-notice` is a GET — so the notice that comes back is about the
    // other person's promotion, and showing it would tell the reader a false
    // thing about their own account. Not asked for at all while the mode is on:
    // the answer would also be cached under this person's key, and its
    // acknowledgement is a POST the mode refuses. It waits until they are
    // themselves again, which is what the stamp on the row is for.
    // Shared query key with the banner — the two of them make one request.
    const { data: viewingAs, isPending: viewAsPending } = useQuery({
        queryKey: authKeys.viewingAs(),
        queryFn: () => viewAsApi.current(),
        enabled: !unattended,
        retry: false,
    });

    const { data: notice } = useQuery({
        queryKey: authKeys.roleNotice(),
        queryFn: () => authApi.getRoleNotice(),
        // Not until the question above has an answer: asked while it is still
        // in flight, the notice would be fetched under this person's key and
        // be about the other one. A check that FAILS is not a reason to
        // withhold it — unknown reads as «not in the mode», the same way the
        // banner draws nothing on a failed check.
        enabled: !unattended && signedIn && !viewAsPending && !viewingAs,
        // Asked once per visit and then left alone. The stamp is written by
        // somebody else's action while this person is signed out, so there is
        // nothing a poll could catch that the next login will not.
        staleTime: Infinity,
        refetchOnWindowFocus: false,
        retry: false,
    });

    const ack = useMutation({
        mutationFn: () => authApi.ackRoleNotice(),
        // Closed either way: a failed ack means the notice comes back at the
        // next login, which is a repetition — dismissing it is not.
        onSettled: () => queryClient.setQueryData(authKeys.roleNotice(), null),
    });

    if (viewingAs || !notice) return null;

    return (
        <Modal
            isOpen
            onClose={() => ack.mutate()}
            title="Вашу роль змінено"
            description={formatStamp(notice.at) || undefined}
            size="sm"
        >
            <div className="flex flex-col gap-4">
                <div className="flex flex-wrap items-center gap-3 text-base font-semibold text-ink">
                    <span className="text-ink-muted line-through">{notice.from_label}</span>
                    <ArrowRight size={18} aria-hidden="true" className="text-accent" />
                    <span>{notice.to_label}</span>
                </div>
                <p className="text-sm leading-relaxed text-ink-muted">
                    Права оновлено - набір екранів, доступних вам, міг змінитися. Якщо чогось не
                    вистачає для роботи, зверніться до керівника.
                </p>
                <Button onClick={() => ack.mutate()} isLoading={ack.isPending}>
                    Зрозуміло
                </Button>
            </div>
        </Modal>
    );
}

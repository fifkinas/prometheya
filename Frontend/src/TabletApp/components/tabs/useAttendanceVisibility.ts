import { useLayoutEffect, useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { SessionCheck } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import { useToast } from '@/components/ui';
import { useUiSettingsAnswer } from '@/features/auth/hooks/useUiSettings';
import { useForemanStore } from '@/store/useForemanStore';

/** Only the two switches this hook owns; the tint beside them is another screen's. */
interface VisibilityPatch {
    show_present?: boolean;
    show_absent?: boolean;
}

/**
 * The attendance tab's «Присутні» / «Відсутні» switches, kept on the account.
 *
 * The owner, 11.09.2026 («К-N11»): the pair used to be session-local, so a
 * shared tablet came back with whatever the last foreman had left on it, and a
 * reload undid the choice the current one had just made. `localStorage` would
 * have been the same defect written down — the browser belongs to the bench,
 * not to the person standing at it.
 *
 * A module of its own beside the tab rather than a hook inside it: a `.tsx`
 * file that exports a component may not also export a hook (react-refresh), and
 * the tab is the only component with any business writing these.
 *
 * The store stays the working copy. `useForemanDashboard` filters the roster on
 * it at every tap, and routing that through a request would mean a list that
 * lags the finger. So a tap moves the store at once and the write follows; a
 * refused write puts the switch back where the server still has it, which is
 * invariant 29 read from the other end.
 */
export function useAttendanceVisibility(): {
    showPresent: boolean;
    showAbsent: boolean;
    setShowPresent: (next: boolean) => void;
    setShowAbsent: (next: boolean) => void;
} {
    const toast = useToast();
    const queryClient = useQueryClient();
    const { settings, fromServer } = useUiSettingsAnswer();

    const showPresent = useForemanStore((state) => state.showPresent);
    const showAbsent = useForemanStore((state) => state.showAbsent);
    const setShowPresentLocally = useForemanStore((state) => state.setShowPresent);
    const setShowAbsentLocally = useForemanStore((state) => state.setShowAbsent);

    /**
     * Whether the account's answer has already been copied into the store.
     *
     * Once, on the way in, and never again — including when the session check
     * answers late. A foreman who switched a list off while the tablet was
     * still asking has already said what he wants, and an answer landing a
     * second later must not turn that list back on under his hand. The next
     * mount reads the cache this hook writes on every save, so the seeding is
     * still the account's choice rather than the last render's.
     */
    const seeded = useRef(false);

    // A layout effect, so the copy lands BEFORE the browser paints. The roster
    // is filtered on the store rather than on what this hook returns, so a seed
    // made in an ordinary effect would draw the whole crew for one frame to
    // somebody who had switched half of it away — the flash this hook exists to
    // avoid, one commit later than the bug it was written for.
    // `ForemanDashboardDirect` holds the session answer before it mounts the
    // dashboard at all, so on the tablet the answer is in hand on the first
    // render and there is nothing left to flash.
    useLayoutEffect(() => {
        // Nothing to seed from until the session check has answered. Seeding
        // from the shipped defaults meanwhile would show the whole roster for a
        // moment to somebody who had asked for half of it.
        if (seeded.current || !fromServer) return;
        seeded.current = true;
        setShowPresentLocally(settings.show_present);
        setShowAbsentLocally(settings.show_absent);
    }, [
        fromServer,
        settings.show_present,
        settings.show_absent,
        setShowPresentLocally,
        setShowAbsentLocally,
    ]);

    const save = useMutation({
        mutationFn: (patch: VisibilityPatch) => authApi.updateUiSettings(patch),
        onSuccess: (saved) => {
            // Written into the cache rather than invalidated: the session check
            // is this tablet's sign-in answer, and refetching it for every tap
            // of a switch is a request per finger movement on the shop floor.
            // An empty cache is left empty — there is nothing to patch.
            queryClient.setQueryData<SessionCheck>(foremanKeys.session(), (old) =>
                old ? { ...old, ui_settings: saved } : old,
            );
        },
        onError: (error: Error, patch) => {
            if (patch.show_present !== undefined) setShowPresentLocally(settings.show_present);
            if (patch.show_absent !== undefined) setShowAbsentLocally(settings.show_absent);
            toast.error(error.message || 'Не вдалося зберегти вибір списків', 6000);
        },
    });

    return {
        showPresent,
        showAbsent,
        setShowPresent: (next: boolean) => {
            seeded.current = true;
            setShowPresentLocally(next);
            save.mutate({ show_present: next });
        },
        setShowAbsent: (next: boolean) => {
            seeded.current = true;
            setShowAbsentLocally(next);
            save.mutate({ show_absent: next });
        },
    };
}

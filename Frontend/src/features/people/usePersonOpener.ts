import { useCallback } from 'react';
import { useNavigate } from 'react-router-dom';

import { personPagePath } from './personPageLink';
import { useOpenProfile } from './ProfileDrawerProvider';

/** What the person page was opened for: the blanks «До заповнення» named. */
export interface PersonPageState {
    highlight?: readonly string[];
}

/**
 * Open a person from any list of the panel — the one card, R4 («Р-27d» 3d-1).
 *
 * The drawer (`PersonProfile`) for a viewer the server reads cards for: the
 * roster rule in `services/person_profile.py` refuses every card but one's own
 * to a session without `submit_reports`, so for that viewer (HR) the drawer
 * would only say «Ця людина не у вашому списку». She goes to the person page
 * instead, which draws the same acts her HR card had, from the roster row her
 * rights already bring. A row of «До заповнення» goes to the page as well,
 * with the blanks it named ringed: the fields to fill are there.
 */
export function usePersonOpener(
    permissions: readonly string[],
): (workerId: number, highlight?: readonly string[]) => void {
    const openProfile = useOpenProfile();
    const navigate = useNavigate();
    const readsCards = permissions.includes('submit_reports');
    return useCallback(
        (workerId: number, highlight?: readonly string[]) => {
            if (readsCards && !highlight?.length) {
                openProfile(workerId);
                return;
            }
            const state: PersonPageState = highlight?.length ? { highlight } : {};
            void navigate(personPagePath(workerId), { state });
        },
        [readsCards, openProfile, navigate],
    );
}

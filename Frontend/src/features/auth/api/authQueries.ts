import { useQuery } from '@tanstack/react-query';
import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';

/**
 * Who does this browser belong to?
 *
 * Runs with a scanned QR code and without one. It used to be gated on
 * `enabled: Boolean(sessionId)`, and that gate was the login loop the shop
 * reported (19.08.2026): a phone opened from its home-screen icon carries no
 * `?session=`, so the question was never asked, a live cookie was never
 * noticed, and the person was handed a login form that cannot succeed without
 * a QR — while the store still showed them a cabinet from a session that had
 * expired hours earlier.
 */
export const useSessionQuery = (sessionId: string | null) => {
    return useQuery({
        // A unique query key. React Query uses it for caching.
        queryKey: authKeys.session(sessionId ?? ''),
        queryFn: () => authApi.checkSession(sessionId),
        retry: false, // Do not hammer the server once the session has expired
        staleTime: 1000 * 60 * 5, // Treat the data as fresh for 5 minutes
    });
};

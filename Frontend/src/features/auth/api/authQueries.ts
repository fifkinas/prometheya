import { useQuery } from '@tanstack/react-query';
import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';

export const useSessionQuery = (sessionId: string) => {
    return useQuery({
        // A unique query key. React Query uses it for caching.
        queryKey: authKeys.session(sessionId),
        queryFn: () => authApi.checkSession(sessionId),
        retry: false, // Do not hammer the server once the session has expired
        staleTime: 1000 * 60 * 5, // Treat the data as fresh for 5 minutes
        enabled: Boolean(sessionId), // Do not issue the request when sessionId is empty
    });
};

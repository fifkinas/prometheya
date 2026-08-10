import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';

export function useProtectedRoute(allowedRoles?: string[]) {
    const navigate = useNavigate();
    const { workerCode, role, clearAuth } = useAuthStore();

    const { isLoading, isError } = useSessionQuery(workerCode || '');

    useEffect(() => {
        if (!isLoading) {
            // If the session went stale on the backend
            if (isError && workerCode) {
                clearAuth();
                return;
            }

            // If the user is signed out, just send them to the login screen (WITHOUT clearAuth!)
            if (!workerCode) {
                void navigate('/', { replace: true });
                return;
            }

            // If the post does not qualify
            if (allowedRoles && role && !allowedRoles.includes(role)) {
                void navigate('/', { replace: true });
            }
        }
    }, [isLoading, isError, workerCode, role, allowedRoles, navigate, clearAuth]);

    return { isLoading, workerCode, role };
}

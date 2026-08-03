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
            // Якщо сесія протухла на бекенді
            if (isError && workerCode) {
                clearAuth();
                return;
            }

            // Якщо юзер розлогінений — просто кидаємо на вхід (БЕЗ clearAuth!)
            if (!workerCode) {
                navigate('/', { replace: true });
                return;
            }

            // Якщо посада не підходить
            if (allowedRoles && role && !allowedRoles.includes(role)) {
                navigate('/', { replace: true });
            }
        }
    }, [isLoading, isError, workerCode, role, allowedRoles, navigate, clearAuth]);

    return { isLoading, workerCode, role };
}
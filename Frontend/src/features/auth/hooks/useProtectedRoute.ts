import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';

export function useProtectedRoute(allowedRoles?: string[]) {
    const navigate = useNavigate();
    const { workerCode, role, clearAuth } = useAuthStore();

    // Проверяем сессию на бэкенде
    const { isLoading, isError } = useSessionQuery(workerCode || '');

    useEffect(() => {
        // Ждем, пока закончится проверка
        if (!isLoading) {
            // Если сессия протухла или нет кода — выкидываем на логин
            if (isError || !workerCode) {
                clearAuth();
                navigate('/', { replace: true });
                return;
            }

            // Если переданы разрешенные роли, и юзер не подходит — выкидываем
            if (allowedRoles && role && !allowedRoles.includes(role)) {
                clearAuth();
                navigate('/', { replace: true });
            }
        }
    }, [isLoading, isError, workerCode, role, allowedRoles, navigate, clearAuth]);

    return {
        isLoading,
        workerCode,
        role
    };
}
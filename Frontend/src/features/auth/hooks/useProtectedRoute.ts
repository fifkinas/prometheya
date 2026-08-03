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
            // Якщо сесія на сервері протухла — очищаємо дані та виходимо
            if (isError) {
                clearAuth();
                return;
            }

            // Якщо ми вже вийшли (немає workerCode), просто редіректимо БЕЗ виклику clearAuth!
            if (!workerCode) {
                navigate('/', { replace: true });
                return;
            }

            // Якщо юзеру сюди не можна за посадою — редіректимо
            if (allowedRoles && role && !allowedRoles.includes(role)) {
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
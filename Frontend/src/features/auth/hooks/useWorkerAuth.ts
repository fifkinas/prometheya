import { useEffect } from 'react';
import { useLoginMutation, useRegisterMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';

export function useWorkerAuth(sessionId: string | null) {
    // Достаем функцию обновления глобального стейта
    const setAuthData = useAuthStore(state => state.setAuthData);

    // Получаем данные из глобального стейта (чтобы вернуть их компонентам)
    const { workerCode, workerName, role } = useAuthStore();

    // 1. Автоматический запрос проверки сессии через React Query
    const { data: sessionData, isLoading: isCheckingSession, isError: isSessionError } = useSessionQuery(sessionId || '');

    // 2. Мутации
    const loginMutation = useLoginMutation();
    const registerMutation = useRegisterMutation();

    // Синхронизируем успешный ответ сессии с глобальным Zustand-стором
    useEffect(() => {
        if (sessionData?.status === 'success') {
            setAuthData({
                workerCode: sessionData.worker_id,
                workerName: sessionData.worker_name,
                role: sessionData.role,
                hasTg: sessionData.has_tg
            });
        }
    }, [sessionData, setAuthData]);

    const login = (contact_info: string) => {
        loginMutation.mutate(
            { session_id: sessionId || '', contact_info },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        setAuthData({
                            workerCode: data.worker_id,
                            workerName: data.worker_name,
                            role: data.role,
                            hasTg: data.has_tg
                        });
                    } else {
                        alert(data.detail || data.message || 'Співробітника не знайдено');
                    }
                }
            }
        );
    };

    const register = (full_name: string, email: string, phone: string, role: string) => {
        registerMutation.mutate(
            { session_id: sessionId || '', full_name, email, phone, role },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        setAuthData({
                            workerCode: data.worker_id,
                            workerName: data.worker_name,
                            role: data.role,
                            hasTg: data.has_tg
                        });
                    } else {
                        alert(`❌ ${data.detail || data.message || 'Помилка сервера'}`);
                    }
                }
            }
        );
    };

    // 🔥 ИСПРАВЛЕННАЯ ЛОГИКА СТАТУСА
    let status: 'checking' | 'needs_interaction' | 'success' | 'error' = 'checking';

    if (isCheckingSession) {
        status = 'checking';
    } else if (isSessionError || sessionData?.status === 'error') {
        status = 'error';
    } else if (workerCode) {
        // Пускаем ТОЛЬКО если Zustand получил реальный ID сотрудника
        status = 'success';
    } else {
        status = 'needs_interaction';
    }

    return {
        status,
        message: sessionData?.detail || sessionData?.message || '',
        workerNumber: workerCode || '',
        workerName: workerName || '',
        role: role || '',
        isSubmitting: loginMutation.isPending || registerMutation.isPending,
        login,
        register
    };
}
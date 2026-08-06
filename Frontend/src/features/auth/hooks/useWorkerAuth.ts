// src/features/auth/hooks/useWorkerAuth.ts
import { useEffect } from 'react';
import { useLoginMutation, useRegisterMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';

export function useWorkerAuth(sessionId: string | null) {
    const setAuthData = useAuthStore(state => state.setAuthData);
    const clearAuth = useAuthStore(state => state.clearAuth);
    const { workerCode, workerName, role } = useAuthStore();

    const { data: sessionData, isLoading: isCheckingSession, isError: isSessionError } = useSessionQuery(sessionId || '');

    const loginMutation = useLoginMutation();
    const registerMutation = useRegisterMutation();

    useEffect(() => {
        if (sessionData?.status === 'success') {
            setAuthData({
                workerCode: sessionData.worker_id,
                workerName: sessionData.worker_name,
                role: sessionData.role,
                hasTg: sessionData.has_tg
            });
        } else if (sessionData?.status === 'not_authorized') {
            // Сервер уже стер протермінований cookie. Якщо цього не зробити тут,
            // залишок у localStorage покаже кабінет для сесії, якої вже немає.
            clearAuth();
        }
    }, [sessionData, setAuthData, clearAuth]);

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
                },
                // 🔥 ФІКС: Тепер UI не буде "зависати" при невірному номері!
                onError: (error: any) => {
                    alert(`❌ Помилка входу: ${error.message || 'Сервер не відповідає'}`);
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
                },
                // 🔥 ФІКС: Виводимо помилку валідації реєстрації
                onError: (error: any) => {
                    alert(`❌ Помилка реєстрації: ${error.message || 'Сервер не відповідає'}`);
                }
            }
        );
    };

    let status: 'checking' | 'needs_interaction' | 'success' | 'error' = 'checking';

    if (isCheckingSession) {
        status = 'checking';
    } else if (isSessionError || sessionData?.status === 'error') {
        status = 'error';
    } else if (workerCode && workerName) {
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
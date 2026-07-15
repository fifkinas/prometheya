import { useState, useEffect } from 'react';

const API_BASE = '/api/v1/auth';

type AuthStatus = 'checking' | 'needs_interaction' | 'success' | 'error';

export function useWorkerAuth(sessionId: string | null) {
    // 1. ЗАЩИТА ОТ ПРОСКАЛЬЗЫВАНИЯ: Начальный статус ВСЕГДА 'checking'
    const [status, setStatus] = useState<AuthStatus>('checking');
    const [message, setMessage] = useState('');
    const [workerNumber, setWorkerNumber] = useState('');
    const [workerName, setWorkerName] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [role, setRole] = useState<string>('worker');

    // 2. Проверка сессии при входе (теперь проверяем ВСЕГДА, даже без sessionId)
    useEffect(() => {
        // Передаем пустую строку, если sessionId нет, чтобы FastAPI не выдал ошибку 422
        const safeSessionId = sessionId || '';

        fetch(`${API_BASE}/check?session_id=${safeSessionId}`, { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') {
                    setStatus('success');
                    setWorkerName(data.worker_name);
                    setWorkerNumber(data.worker_id);
                    setRole(data.role);
                } else if (data.status === 'not_authorized') {
                    // Куки нет — спокойно показываем форму входа
                    setStatus('needs_interaction');
                } else {
                    setStatus('error');
                    setMessage(data.message || 'Помилка сесії');
                }
            })
            .catch(() => {
                setStatus('error');
                setMessage('Помилка зв\'язку з сервером');
            });
    }, [sessionId]);

    // 3. Вход в систему
    const login = async (contact_info: string, pin_code: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/login`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId || '', contact_info, pin_code })
            });
            const data = await response.json();
            if (data.status === 'success') {
                setStatus('success');
                setWorkerName(data.worker_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                alert(data.message || 'Співробітника не знайдено або невірний PIN.');
            }
        } catch {
            alert('Помилка зв\'язку з сервером');
        } finally {
            setIsSubmitting(false);
        }
    };

    // 4. Регистрация
    const register = async (full_name: string, email: string, phone: string, pin_code: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId || '', full_name, email, phone, pin_code })
            });
            const data = await response.json();
            if (data.status === 'success') {
                setStatus('success');
                setWorkerName(full_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                alert(data.message || 'Помилка сервера');
            }
        } catch {
            alert('Не вдалося відправити дані');
        } finally {
            setIsSubmitting(false);
        }
    };

    return { status, message, workerNumber, workerName, role, isSubmitting, login, register };
}
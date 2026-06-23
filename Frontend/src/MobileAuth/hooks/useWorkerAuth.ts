import { useState, useEffect } from 'react';

const API_BASE = '/api/v1/auth';

export function useWorkerAuth(sessionId: string | null) {
    const [status, setStatus] = useState<'checking' | 'needs_interaction' | 'success' | 'error'>(sessionId ? 'checking' : 'error');
    const [message, setMessage] = useState(sessionId ? '' : 'Неверный код сессии');
    const [workerNumber, setWorkerNumber] = useState('');
    const [workerName, setWorkerName] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [role, setRole] = useState<string>('worker');

    // 1. Проверка сессии при входе
    useEffect(() => {
        if (!sessionId) return;
        fetch(`${API_BASE}/check?session_id=${sessionId}`, { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') {
                    setStatus('success');
                    setWorkerName(data.worker_name);
                    setWorkerNumber(data.worker_id);
                    setRole(data.role);
                } else if (data.status === 'not_authorized') {
                    setStatus('needs_interaction');
                } else {
                    setStatus('error');
                    setMessage(data.message || 'Ошибка сессии');
                }
            })
            .catch(() => {
                setStatus('error');
                setMessage('Ошибка связи с сервером');
            });
    }, [sessionId]);

    // 2. Вход в систему (ДОБАВЛЕН pin_code)
    const login = async (contact_info: string, pin_code: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/login`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId, contact_info, pin_code }) // <-- Отправляем PIN
            });
            const data = await response.json();
            if (data.status === 'success') {
                setStatus('success');
                setWorkerName(data.worker_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                alert(data.message || 'Сотрудник не найден или неверный PIN.');
            }
        } catch {
            alert('Ошибка связи с сервером');
        } finally {
            setIsSubmitting(false);
        }
    };

    // 3. Регистрация (ДОБАВЛЕН pin_code)
    const register = async (full_name: string, email: string, phone: string, pin_code: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId, full_name, email, phone, pin_code }) // <-- Отправляем PIN
            });
            const data = await response.json();
            if (data.status === 'success') {
                setStatus('success');
                setWorkerName(full_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                alert(data.message || 'Ошибка сервера');
            }
        } catch {
            alert('Не удалось отправить данные');
        } finally {
            setIsSubmitting(false);
        }
    };

    return { status, message, workerNumber, workerName, role, isSubmitting, login, register };
}
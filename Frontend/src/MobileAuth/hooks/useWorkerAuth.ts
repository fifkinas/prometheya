import { useState, useEffect } from 'react';

const API_BASE = '/api/v1/auth';

type AuthStatus = 'checking' | 'needs_interaction' | 'success' | 'error';

export function useWorkerAuth(sessionId: string | null) {
    const [status, setStatus] = useState<AuthStatus>('checking');
    const [message, setMessage] = useState('');
    const [workerNumber, setWorkerNumber] = useState('');
    const [workerName, setWorkerName] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [role, setRole] = useState<string>('worker');

    useEffect(() => {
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
                    setStatus('needs_interaction');
                } else {
                    setStatus('error');
                    setMessage(data.detail || data.message || 'Помилка сесії');
                }
            })
            .catch(() => {
                setStatus('error');
                setMessage('Помилка зв\'язку з сервером');
            });
    }, [sessionId]);

    const login = async (contact_info: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/login`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId || '', contact_info, pin_code: "" })
            });
            const data = await response.json();

            // 🔥 ФІКС: Перевіряємо response.ok
            if (response.ok && data.status === 'success') {
                setStatus('success');
                setWorkerName(data.worker_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                // 🔥 ФІКС: Читаємо реальну помилку з бекенда (data.detail)
                alert(data.detail || data.message || 'Співробітника не знайдено');
            }
        } catch {
            alert('Помилка зв\'язку з сервером');
        } finally {
            setIsSubmitting(false);
        }
    };

    const register = async (full_name: string, email: string, phone: string) => {
        setIsSubmitting(true);
        try {
            const response = await fetch(`${API_BASE}/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId || '', full_name, email, phone, pin_code: "" })
            });
            const data = await response.json();

            if (response.ok && data.status === 'success') {
                setStatus('success');
                setWorkerName(full_name);
                setWorkerNumber(data.worker_id);
                setRole(data.role);
            } else {
                // 🔥 ФІКС: Читаємо реальну помилку (напр. "Такий номер вже існує")
                alert(data.detail || data.message || 'Помилка сервера');
            }
        } catch {
            alert('Не вдалося відправити дані');
        } finally {
            setIsSubmitting(false);
        }
    };

    return { status, message, workerNumber, workerName, role, isSubmitting, login, register };
}